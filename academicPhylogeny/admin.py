from django.contrib import admin, messages
from django.db import models
from academicPhylogeny.models import (
    LegacyPicture, PhD, PhDupdate, QuizRound, UserProfile, UserProfilePicture, frequently_asked_question,
    school, socialMediaPosts, specialization, userContact,
)
from ajax_select import make_ajax_form
from django.forms import Script
import json


class AjaxSelectAdminMixin:
    """Add jQuery UI to admin pages that use ajax_select widgets.

    AJAX_SELECT_BOOTSTRAP is off (the public site loads jQuery itself), so the
    admin has to provide jQuery UI. It must load after Django's jQuery and
    before jquery.init.js, which removes jQuery from window.
    """

    class Media:
        js = [
            "admin/js/vendor/jquery/jquery.js",
            Script("https://code.jquery.com/ui/1.14.2/jquery-ui.min.js",
                   integrity="sha384-tBcEcHGtNy7/Mx08+YxuvQ6v6s0N2jgehtFiT+bLtGwTj/txXtB/L5GqXfggm5sS",
                   crossorigin="anonymous"),
            "ajax_select/js/ajax_select.js",
            "admin/js/jquery.init.js",
        ]
        css = {"all": ["https://code.jquery.com/ui/1.14.2/themes/base/jquery-ui.min.css"]}

# Register your models here.

class UserContactAdmin(admin.ModelAdmin):
    search_fields = ["last_name","first_name","message", "email"]
    list_display = ["last_name","first_name","date_sent",'dealt_with']

class PhDAdmin(AjaxSelectAdminMixin, admin.ModelAdmin):
    search_fields = ["lastName","firstName","id"]
    list_filter = ["never_post_to_bluesky", "validated", "school"]
    list_editable = ["validated"]
    list_display = ["id",'__str__',"year", "school", "validated","submitter_email","source_of_info"]
    form = make_ajax_form(PhD, {
        'advisor': 'PhD',  # ManyToManyField
        'school': 'school',  # ForeignKeyField
        'specialization': 'specialization'
    })
class SchoolAdmin(admin.ModelAdmin):
    search_fields = ["name",]
    list_display = ["id","name"]


class FAQadmin(admin.ModelAdmin):
    list_display = ("heading","published","displayOrder")
    list_filter = ("published",)
    list_editable = ("published","displayOrder")

class UserProfilePictureAdmin(admin.ModelAdmin):
    list_display = ("photo", "associated_UserProfile")

# def updatePhDObject(modeladmin, request, queryset):
#     for obj in queryset:
#         dict = json.loads(obj.suggested_update_fixture)
#         PhD_obj = PhD.objects.get(pk=dict["id"])
#         PhD_obj.firstName = dict["firstName"]
#         PhD_obj.lastName = dict["lastName"]
#         PhD_obj.year = dict["year"]
#         PhD_obj.school = school.objects.get(pk=dict["school"])
#
#         PhD_obj.specialization.clear()
#         for special in dict["specialization"]:
#             PhD_obj.specialization.add(special)
#
#         PhD_obj.advisor.clear()
#         for advisor in dict["advisor"]:
#             PhD_obj.advisor.add(advisor)
#
#         PhD_obj.save()
#         messages.add_message(request, messages.INFO, "%s has been updated successfully" % (PhD_obj.__unicode__()))
#         obj.moderator_approved = True
#         obj.approver = request.user
#         obj.save()

class PhDUpdateAdmin(admin.ModelAdmin):
    list_display = ("date_sent","moderator_approved", "submitter_user", "source_of_info")
    #actions= [updatePhDObject]
    #this action is much better done using the /validate/ url which hits ValidateView

class UserProfileAdmin(admin.ModelAdmin):
    formfield_overrides = {models.URLField: {"assume_scheme": "https"}}
    list_display = ("id","user_email","associated_PhD","moderator_approved", "current_position","current_affiliation","research_website", "feature_on_bluesky")
    list_editable = ("moderator_approved",)
    search_fields = ("user__email","associated_PhD__firstName","associated_PhD__lastName")

class SocialMediaPostsAdmin(admin.ModelAdmin):
    list_display = ("PhD", "date_posted", "bluesky", "facebook", "twitter")

class SpecializationAdmin(admin.ModelAdmin):
    list_display = ("id", "name")

class LegacyPictureAdmin(AjaxSelectAdminMixin, admin.ModelAdmin):
    form = make_ajax_form(LegacyPicture,
                          {'associated_PhD':'PhD'}
                          )

class QuizRoundAdmin(admin.ModelAdmin):
    # for moderating the leaderboard: hide or delete entries
    list_display = ("name", "score", "time_taken", "finished_at", "hidden")
    list_editable = ("hidden",)
    list_filter = ("hidden", "finished_at")
    search_fields = ("name",)
    ordering = ("-finished_at",)
    fields = ("name", "score", "time_taken", "finished_at", "hidden")
    readonly_fields = ("name", "score", "time_taken", "finished_at")
    actions = ["hide_entries", "show_entries"]

    def get_queryset(self, request):
        # rounds without a name aren't on the leaderboard, and get deleted after a day
        return super().get_queryset(request).exclude(name="").defer("questions", "answers")

    def has_add_permission(self, request):
        return False

    @admin.action(description="Hide from the leaderboard", permissions=["change"])
    def hide_entries(self, request, queryset):
        self.message_user(request, "Entries hidden: %d" % queryset.update(hidden=True))

    @admin.action(description="Show on the leaderboard", permissions=["change"])
    def show_entries(self, request, queryset):
        self.message_user(request, "Entries shown: %d" % queryset.update(hidden=False))

admin.site.register(QuizRound, QuizRoundAdmin)
admin.site.register(frequently_asked_question,FAQadmin)
admin.site.register(school, SchoolAdmin)
admin.site.register(PhD, PhDAdmin)
admin.site.register(userContact, UserContactAdmin)
admin.site.register(PhDupdate, PhDUpdateAdmin)
admin.site.register(UserProfile, UserProfileAdmin)
admin.site.register(socialMediaPosts, SocialMediaPostsAdmin)
admin.site.register(specialization, SpecializationAdmin)
admin.site.register(UserProfilePicture, UserProfilePictureAdmin)
admin.site.register(LegacyPicture, LegacyPictureAdmin)
