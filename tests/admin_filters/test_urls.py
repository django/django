from django.contrib import admin
from django.contrib.auth.models import User
from django.urls import path

from .models import Book, ImprovedBook
from .tests import (
    AutocompleteBookAdmin,
    AutocompleteFilterUserAdmin,
    CustomMediaBookAdmin,
    ImprovedBookAdmin,
    NoPermissionUserAdmin,
    RestrictedAuthorUserAdmin,
)

autocomplete_test_site = admin.AdminSite(name="autocomplete_filter_admin")
autocomplete_test_site.register(User, AutocompleteFilterUserAdmin)
autocomplete_test_site.register(Book, AutocompleteBookAdmin)
autocomplete_test_site.register(ImprovedBook, ImprovedBookAdmin)

restricted_autocomplete_site = admin.AdminSite(name="restricted_autocomplete_admin")
restricted_autocomplete_site.register(User, RestrictedAuthorUserAdmin)
restricted_autocomplete_site.register(Book, AutocompleteBookAdmin)

no_perm_autocomplete_site = admin.AdminSite(name="noperm_autocomplete_admin")
no_perm_autocomplete_site.register(User, NoPermissionUserAdmin)
no_perm_autocomplete_site.register(Book, AutocompleteBookAdmin)

custom_media_site = admin.AdminSite(name="custom_media_site")
custom_media_site.register(Book, CustomMediaBookAdmin)

urlpatterns = [
    path("autocomplete_admin/", autocomplete_test_site.urls),
    path("restricted_autocomplete_admin/", restricted_autocomplete_site.urls),
    path("noperm_autocomplete_admin/", no_perm_autocomplete_site.urls),
    path("custom_media_admin/", custom_media_site.urls),
]
