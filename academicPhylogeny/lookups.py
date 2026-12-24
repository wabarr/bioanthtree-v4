from ajax_select import register, LookupChannel
from .models import school, PhD, specialization
from django.db.models import Value
from django.db.models.functions import Concat
from django.utils.html import format_html

@register('school')
class TagLookup(LookupChannel):

    model = school

    def get_query(self, q, request):
        return self.model.objects.filter(name__contains=q)

    def format_item_display(self, item):
        return format_html("<div class='chip blue darken-1 white-text'>{}</div>", item.name)

    def check_auth(self, request):
            return True

@register('PhD')
class PhDLookup(LookupChannel):

    model = PhD

    def check_auth(self, request):
            return True

    def get_query(self, q, request):
        queryset = PhD.objects.annotate(fullName=Concat('firstName',Value(' '),'lastName'))
        # Match each word separately, so "David Frayer" finds "David Wayne Frayer"
        for word in q.split():
            queryset = queryset.filter(fullName__icontains=word)
        return queryset

    def format_item_display(self, item):
        return format_html("<div class='chip'>{} {}</div>", item.firstName, item.lastName)

@register('specialization')
class SpecializationLookup(LookupChannel):

    model = specialization

    def get_query(self, q, request):
        return self.model.objects.filter(name__contains=q)
    def check_auth(self, request):
            return True