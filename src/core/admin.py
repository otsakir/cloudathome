from django.contrib import admin
from django.urls import reverse
from django.utils.html import format_html

from core.models import Home, HomeBaseDomain


@admin.register(Home)
class HomeAdmin(admin.ModelAdmin):
    list_display = ('home_index', 'user', 'slug')
    # slug: the home-side client stores it and builds every API URL from it.
    # home_index: determines the SSH username and port block.
    # Changing either after claim silently breaks the home.
    readonly_fields = ('home_index', 'slug')
    search_fields = ('slug', 'user__username')

    # Homes are created only by claim_home (POST /api/homes/), which also
    # sets up the Linux user, SSH key and slug; an admin-added row would have none.
    def has_add_permission(self, request):
        return False


@admin.register(HomeBaseDomain)
class HomeBaseDomainAdmin(admin.ModelAdmin):
    list_display = ('domain', 'home_link', 'owner', 'created_at')
    list_select_related = ('home__user',)
    search_fields = ('domain', 'home__slug', 'home__user__username')
    ordering = ('domain',)

    @admin.display(description='Home', ordering='home__slug')
    def home_link(self, obj):
        url = reverse('admin:homes_home_change', args=[obj.home_id])
        return format_html('<a href="{}">{}</a>', url, obj.home.slug)

    @admin.display(description='Owner', ordering='home__user__username')
    def owner(self, obj):
        return obj.home.user

    # Read-only: base domains go through BaseDomainService (POST/DELETE
    # /api/homes/<slug>/base-domains/), which enforces PSL registrability,
    # cross-home overlap, the CAH_HOSTNAME reservation, and refuses removal
    # while live HAProxy mappings exist under the domain. The admin would
    # bypass all of that, and reassigning `home` would leave mappings
    # pointing at the old home's tunnel.
    def has_add_permission(self, request):
        return False

    def has_change_permission(self, request, obj=None):
        return False

    def has_delete_permission(self, request, obj=None):
        return False
