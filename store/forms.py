from django import forms
from django.contrib.auth.models import User
from django.contrib.auth.password_validation import validate_password
from allauth.socialaccount.forms import SignupForm as SocialSignupForm
from .models import Review, Enquiry, UserProfile, Product


def normalize_phone(raw):
    """'+91 95002-95991', '09500295991', '9500295991' -> '9500295991' (last 10 digits)."""
    digits = ''.join(ch for ch in (raw or '') if ch.isdecimal())
    if len(digits) > 10:
        digits = digits[-10:]
    return digits


class CustomerRegistrationForm(forms.Form):
    full_name = forms.CharField(max_length=200, widget=forms.TextInput(attrs={'placeholder': 'Full Name'}))
    phone = forms.CharField(max_length=20, widget=forms.TextInput(attrs={'placeholder': 'Phone Number'}))
    email = forms.EmailField(max_length=150, required=True, error_messages={'required': 'Email address is required.'},
                             widget=forms.EmailInput(attrs={'placeholder': 'Email (this is your login)'}))
    password = forms.CharField(widget=forms.PasswordInput(attrs={'placeholder': 'Password'}))
    confirm_password = forms.CharField(widget=forms.PasswordInput(attrs={'placeholder': 'Confirm Password'}))

    def clean_phone(self):
        phone = normalize_phone(self.cleaned_data.get('phone'))
        if len(phone) != 10 or phone[0] not in '6789':
            raise forms.ValidationError("Please enter a valid 10-digit mobile number.")
        if User.objects.filter(username=phone).exists() or UserProfile.objects.filter(phone__endswith=phone).exists():
            raise forms.ValidationError("An account with this phone number already exists. Please sign in instead.")
        return phone

    def clean_email(self):
        email = (self.cleaned_data.get('email') or '').strip().lower()
        if not email:
            raise forms.ValidationError("Email address is required.")
        if (User.objects.filter(email__iexact=email).exists()
                or User.objects.filter(username__iexact=email).exists()):
            from allauth.socialaccount.models import SocialAccount
            if SocialAccount.objects.filter(user__email__iexact=email, provider='google').exists():
                raise forms.ValidationError("This email is already registered via Google. Please use \"Continue with Google\" to sign in instead.")
            raise forms.ValidationError("An account with this email already exists. Please sign in instead.")
        return email

    def clean_password(self):
        password = self.cleaned_data.get('password')
        if password:
            validate_password(password, User(email=self.cleaned_data.get('email') or '', first_name=(self.cleaned_data.get('full_name') or '')[:150]))
        return password

    def clean(self):
        cleaned_data = super().clean()
        password = cleaned_data.get('password')
        confirm = cleaned_data.get('confirm_password')
        if password and confirm and password != confirm:
            raise forms.ValidationError("Passwords do not match.")
        return cleaned_data


class ReviewForm(forms.ModelForm):
    class Meta:
        model = Review
        fields = ['reviewer_name', 'rating', 'title', 'body', 'photo']
        widgets = {
            'reviewer_name': forms.TextInput(attrs={'placeholder': 'Your name'}),
            'rating': forms.RadioSelect(choices=[(i, f'{i}★') for i in range(1, 6)]),
            'title': forms.TextInput(attrs={'placeholder': 'Review title'}),
            'body': forms.Textarea(attrs={'rows': 4, 'placeholder': 'Share your experience...'}),
        }

    def clean_photo(self):
        photo = self.cleaned_data.get('photo')
        if photo and hasattr(photo, 'size') and photo.size > 8 * 1024 * 1024:
            raise forms.ValidationError('Photo is too large (max 8 MB).')
        return photo


class ContactChecks:
    """Phone and photo checks shared by the two message forms."""
    def clean_phone(self):
        phone = normalize_phone(self.cleaned_data.get('phone'))
        if len(phone) != 10:
            raise forms.ValidationError('Please enter a valid 10-digit mobile number.')
        return phone

    def clean_image(self):
        image = self.cleaned_data.get('image')
        if image and hasattr(image, 'size') and image.size > 8 * 1024 * 1024:
            raise forms.ValidationError('Image is too large (max 8 MB).')
        return image


class EnquiryForm(ContactChecks, forms.ModelForm):
    class Meta:
        model = Enquiry
        fields = ['full_name', 'phone', 'email', 'subject', 'message', 'image']
        widgets = {
            'full_name': forms.TextInput(attrs={'placeholder': 'Full Name'}),
            'phone': forms.TextInput(attrs={'placeholder': 'Phone Number'}),
            'email': forms.EmailInput(attrs={'placeholder': 'Email Address'}),
            'subject': forms.TextInput(attrs={'placeholder': 'What can we help you with?'}),
            'message': forms.Textarea(attrs={'rows': 5, 'placeholder': 'Your message...'}),
        }


class CustomEnquiryForm(ContactChecks, forms.ModelForm):
    """Customer's product customization request — saved as an Enquiry of type
    'customization' and shown on its own page in the staff portal."""
    # One or many products. Leave empty for "not sure / my own idea".
    products = forms.ModelMultipleChoiceField(
        queryset=Product.objects.filter(is_active=True), required=False,
    )
    quantity = forms.IntegerField(required=False, min_value=1, max_value=100000, error_messages={
        'max_value': 'Please enter a quantity of 100000 or less.'})

    class Meta:
        model = Enquiry
        fields = ['full_name', 'phone', 'email', 'products', 'quantity', 'budget', 'message', 'image']

    def __init__(self, data=None, *args, **kwargs):
        # Older clients/links send a single `product` — treat it as a one-item `products`.
        if data is not None and 'products' not in data and data.get('product') and len(str(data['product'])) < 12:
            data = data.copy()
            data.setlist('products', [data.get('product')]) if hasattr(data, 'setlist') else data.update({'products': [data.get('product')]})
        super().__init__(data, *args, **kwargs)
        self.fields['email'].required = False   # phone is the main contact; email is optional

    def save(self, commit=True):
        obj = super().save(commit=False)
        chosen = list(self.cleaned_data.get('products') or [])
        obj.product = chosen[0] if chosen else None
        obj.enquiry_type = Enquiry.TYPE_CUSTOMIZATION
        label = ', '.join(p.name for p in chosen) if chosen else 'custom idea'
        obj.subject = ('Customization: ' + label)[:200]
        if commit:
            obj.save()
            self._save_m2m()      # stores every selected product
        return obj


class CheckoutForm(forms.Form):
    full_name = forms.CharField(max_length=200)
    phone = forms.CharField(max_length=20)
    alternate_phone = forms.CharField(max_length=20, required=False)
    email = forms.EmailField(max_length=254, error_messages={
        'required': 'Enter your email. We send your order updates and invoice there.', 'invalid': 'Enter a valid email address.'})
    address_line1 = forms.CharField(max_length=250, required=False)   # Flat / House no. / Building
    address_line2 = forms.CharField(max_length=250, required=False)   # Area / Street / Village
    landmark = forms.CharField(max_length=200, required=False)
    # Legacy single-box address (older clients/tests) — used when address_line1 is not sent.
    address = forms.CharField(required=False, widget=forms.Textarea(attrs={'rows': 3}))
    city = forms.CharField(max_length=100)
    state = forms.CharField(max_length=100)
    pincode = forms.CharField(max_length=10)

    def clean(self):
        data = super().clean()
        line1 = (data.get('address_line1') or '').strip()
        line2 = (data.get('address_line2') or '').strip()
        landmark = (data.get('landmark') or '').strip()
        if not line1:
            legacy = (data.get('address') or '').strip()
            if not legacy:
                self.add_error('address_line1', 'Please enter your flat / house no. / building.')
                return data
            line1 = legacy
        parts = [line1]
        if line2:
            parts.append(line2)
        if landmark:
            parts.append('Near ' + landmark)
        data['address_line1'], data['address_line2'], data['landmark'] = line1, line2, landmark
        data['address'] = ', '.join(parts)
        return data


class CustomSocialSignupForm(SocialSignupForm):
    """
    Shown once, only to brand-new Google sign-ups (existing accounts with a
    matching email are auto-connected and never see this). Lets them confirm
    their name and requires Terms & Conditions agreement before the account
    is actually created — keeping Google sign-up consistent with the site's
    own registration flow instead of skipping the terms step entirely.
    """
    full_name = forms.CharField(max_length=200, required=True, widget=forms.TextInput(attrs={'placeholder': 'Your full name', 'class': 'form-input'}))
    agree_terms = forms.BooleanField(required=True, error_messages={'required': 'Please agree to the Terms & Conditions to create an account.'})

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        initial_name = (self.sociallogin.user.get_full_name() or '').strip()
        if initial_name:
            self.fields['full_name'].initial = initial_name
        # Email comes from Google and shouldn't be hand-edited here.
        if 'email' in self.fields:
            self.fields['email'].widget.attrs['readonly'] = True
            self.fields['email'].widget.attrs['class'] = 'form-input'
            self.fields['email'].widget.attrs['style'] = 'background:#f0f0f0;color:var(--text-muted);cursor:not-allowed;'

    def clean_email(self):
        """The form shows Google's email read-only, but a browser can still send
        another one. Only the address Google confirmed is ever used."""
        proven = [e.email for e in self.sociallogin.email_addresses if e.verified] or [self.sociallogin.user.email]
        self.cleaned_data['email'] = (proven[0] or '').strip().lower()
        return super().clean_email()

    def save(self, request):
        user = super().save(request)
        full_name = (self.cleaned_data.get('full_name') or '').strip()
        if full_name:
            parts = full_name.split(' ', 1)
            user.first_name = parts[0][:150]
            user.last_name = parts[1][:150] if len(parts) > 1 else ''
            user.save(update_fields=['first_name', 'last_name'])
        return user
