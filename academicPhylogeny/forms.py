from django.core.exceptions import NON_FIELD_ERRORS
from django.forms import ValidationError
from django.utils.datastructures import MultiValueDictKeyError
from django.contrib.auth.models import User as UserTable
from django.forms import ModelForm, CharField, EmailField, Form, ModelChoiceField, URLField
from django.forms.widgets import PasswordInput
from ajax_select.fields import AutoCompleteSelectField, AutoCompleteSelectMultipleField
from django.conf import settings
from .change_email import email_taken
from .models import PhD, PhDupdate, User, UserProfile, UserProfilePicture, school, specialization, userContact
import re
import requests

class SchoolAddForm(ModelForm):
    class Meta:
        model = school
        fields = ('name',)

class SchoolForm(ModelForm):

    class Meta:
        model = school
        fields=["search_by_school"]

    search_by_school = AutoCompleteSelectField("school",required=False, help_text=None)

class PhDAddForm(ModelForm):
    class Meta:
        model = PhD
        fields = ["firstName","lastName","year","school","advisor","specialization", "id", "submitter_email", "source_of_info", "submitter_user"]
        error_messages = {
            NON_FIELD_ERRORS: {
                "unique_together": "Someone with exactly this name is already in the database. "
                                   "If this is a different person, add a middle name or initial.",
            }
        }
    school = AutoCompleteSelectField("school", help_text=None)
    advisor = AutoCompleteSelectMultipleField("PhD", required=True, help_text=None)

class PhD_form_for_ajax_selects_search(ModelForm):

    class Meta:
        model = PhD
        fields=["search_by_name"]

    search_by_name = AutoCompleteSelectField("PhD",required=False, help_text=None)

class PhDEditForm(ModelForm):
    #for authenticated users to edit their own entries
    class Meta:
        model=PhD
        fields = ["firstName", "lastName", "year", "school", "advisor", "specialization", "id"]
    school = AutoCompleteSelectField("school", help_text=None)
    advisor = AutoCompleteSelectMultipleField("PhD", required=True, help_text=None)

class PhDUpdateForm(ModelForm):
    #for unauthenticated users to suggest entries that require moderator validation
    class Meta:
        model=PhDupdate
        fields = ["suggested_update_fixture", "submitter_email", "source_of_info", "PhD",  "submitter_user"]

#class suggestedPhDTextUpdateForm(ModelForm):

#    class Meta:
#       model = suggestedPhDTextUpdate
#        fields = ["PhD", "field", "value"]

#    PhD = AutoCompleteSelectField("PhD",required=True, help_text=None)
#    field = forms.ChoiceField(choices = CHOICES_editable_fields)

class UserContactAddForm(ModelForm):
    class Meta:
        model=userContact
        exclude=["dealt_with","admin_notes","date_last_modified","date_sent"]

    def clean(self):
        try:
            if self.data['g-recaptcha-response']:
                try:
                    r = requests.post("https://www.google.com/recaptcha/api/siteverify",
                                  data={"secret":settings.RECAPTCHA_SECRET,
                                        "response":self.data['g-recaptcha-response']}, timeout=5)
                except:
                    raise ValidationError("Something went wrong with the recaptcha. Try another one please!")

                if not r.status_code == 200:
                    raise ValidationError("Something went wrong with the recaptcha. Try another one please!")

                if r.json()["success"] == True:
                    return super().clean()
                else:
                    raise ValidationError("We can't determine that you aren't a robot.")
            else:
                raise ValidationError("You must prove you are not a robot before you can submit.")
        except MultiValueDictKeyError:
            raise ValidationError("You must prove you are not a robot before you can submit.")


class UserCreateForm(ModelForm):
    class Meta:
        model=User
        fields=('username', 'first_name','last_name', 'email', 'password')
    username = CharField(required=True)
    first_name = CharField(required=True)
    last_name = CharField(required=True)
    email = EmailField(required=True)
    password = CharField(widget=PasswordInput, required=True)

    def clean(self):
        cleaned_data = super().clean()
        theEmail = cleaned_data["email"]
        suffixes = [r"\.edu", r"\.ca", r"\.au", r"\.uk", r"\.nz", r"\.za", r"\.gov", r"\.br", r"mpg\.de", r"\.mil"]
        edu  = re.compile("|".join([suffix + "$" for suffix in suffixes]))
        if not re.search(edu, theEmail):
            raise ValidationError("Error: To reduce spam requests, we can only accept email addresses with certain suffixes. Please contact admins if you need an exception. Allowable email suffixes: %s. " %(",".join(suffixes).replace("\\", " ")))
        existingUser = UserTable.objects.filter(email=theEmail)
        if existingUser.count() > 0:
            raise ValidationError("Error: This email address is already associated with a user account")

        ### also double check the mailchimp list to be safe
        #get_URL = MAILCHIMP_URL + "/" + hashlib.md5(theEmail.lower()).hexdigest()
        #r = requests.get(get_URL,auth=auth)
        #if r.status_code == 200:
        #    raise ValidationError("Error: This email address is already associated with a user account")

    def save(self, commit=True):
        m = super().save(commit=True)
        auth = ("physphylo", settings.MAILCHIMP_API_KEY)
        post_url = settings.MAILCHIMP_URL
        data = {
            "email_address": m.email,
            "status": "subscribed",
            "merge_fields": {
                "FNAME": m.first_name,
                "LNAME": m.last_name,
                "REGISTERED":"True"
            }
        }
        if post_url:
            requests.post(url=post_url, auth=auth, json=data, timeout=10)
        return m





class ChangeEmailForm(Form):
    # any address is fine here: unlike at signup, the person already has an account
    new_email = EmailField(max_length=254, label="New email address")
    password = CharField(widget=PasswordInput(attrs={"autocomplete": "current-password"}), label="Your current password",
                         strip=False)

    def __init__(self, *args, user, **kwargs):
        self.user = user
        super().__init__(*args, **kwargs)

    def clean_new_email(self):
        email = self.cleaned_data["new_email"]
        if email == self.user.email:
            raise ValidationError("This is already your email address.")
        if email_taken(email, self.user):
            raise ValidationError("This email address is already associated with a user account.")
        return email

    def clean_password(self):
        password = self.cleaned_data["password"]
        if not self.user.check_password(password):
            raise ValidationError("That password isn't right.")
        return password


class UserProfilePictureForm(ModelForm):
    class Meta:
        model = UserProfilePicture
        fields = ("associated_UserProfile", "photo")


class UserProfileForm(ModelForm):
    class Meta:
        model = UserProfile
        fields=('user',"associated_PhD")
    associated_PhD = AutoCompleteSelectField("PhD", required=True, help_text=None, label="Search")

class UserProfileEditForm(ModelForm):
    research_website = URLField(required=False, assume_scheme="https")

    class Meta:
        model = UserProfile
        fields = ('current_position','current_affiliation', "research_website", 'research_blurb', "feature_on_bluesky")

class PhDValidateForm(ModelForm):
    class Meta:
        model = PhD
        fields = ["firstName", "lastName", "specialization", "year", "school", "advisor", "id"]
    #advisor = AutoCompleteSelectField("PhD", required=True, help_text=None)

class MailingListOptInForm(Form):
    first_name = CharField(required=True)
    last_name = CharField(required=True)
    email = EmailField(required=True)

class SpecializationForm(Form):
    specialization = ModelChoiceField(specialization.objects.all())