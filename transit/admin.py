from django.contrib import admin

from .models import Fare, Route, Stop


class StopInline(admin.TabularInline):
    model = Stop
    extra = 0


@admin.register(Route)
class RouteAdmin(admin.ModelAdmin):
    list_display = ("id", "code", "agency", "is_active")
    search_fields = ("code",)
    inlines = [StopInline]


@admin.register(Fare)
class FareAdmin(admin.ModelAdmin):
    list_display = ("route", "is_ac", "boarding_sequence", "destination_sequence", "amount_paise")
    list_filter = ("is_ac",)
    raw_id_fields = ("route",)
