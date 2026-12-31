"""Existing Django moderator permissions; only reported messages are reviewable."""
from django.contrib import admin
from .models import Report, Membership, Profile


@admin.register(Report)
class ReportAdmin(admin.ModelAdmin):
    list_display = ('id', 'created_at', 'resolved')
    readonly_fields = ('message', 'reporter', 'reason', 'created_at', 'reported_text')
    fields = readonly_fields + ('resolved',)
    actions = ['hide_reported_messages']

    def reported_text(self, obj):
        return obj.message.body

    def has_add_permission(self, request):
        return False

    def has_delete_permission(self, request, obj=None):
        return False

    @admin.action(description='Hide reported messages and resolve reports', permissions=['change'])
    def hide_reported_messages(self, request, queryset):
        from .models import Message
        Message.objects.filter(pk__in=queryset.values('message_id')).update(hidden=True)
        queryset.update(resolved=True)


@admin.register(Membership)
class MembershipAdmin(admin.ModelAdmin):
    list_display = ('community', 'profile', 'joined_at', 'revoked')
    readonly_fields = ('community', 'profile', 'joined_at')
    def has_add_permission(self, request):
        return False
    def has_delete_permission(self, request, obj=None):
        return False


@admin.register(Profile)
class ProfileAdmin(admin.ModelAdmin):
    list_display = ('learner_id', 'display_name', 'suspended')
    readonly_fields = ('learner_id', 'display_name', 'has_photo')
    def has_add_permission(self, request):
        return False
    def has_delete_permission(self, request, obj=None):
        return False
