from django.contrib import admin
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


admin.site.register(HomeBaseDomain)
