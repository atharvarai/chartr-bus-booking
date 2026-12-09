from django.contrib import admin

from .models import Booking, Payment


class PaymentInline(admin.StackedInline):
    model = Payment
    extra = 0
    can_delete = False
    readonly_fields = ("provider_reference", "transaction_id", "check_count", "last_checked_at", "resolved_at")


@admin.register(Booking)
class BookingAdmin(admin.ModelAdmin):
    list_display = ("reference", "passenger", "route", "fare_paise", "status", "created_at")
    list_filter = ("status",)
    search_fields = ("reference", "passenger__username")
    raw_id_fields = ("passenger", "route", "boarding_stop", "destination_stop")
    inlines = [PaymentInline]


@admin.register(Payment)
class PaymentAdmin(admin.ModelAdmin):
    list_display = ("booking", "status", "amount_paise", "transaction_id", "check_count", "next_check_at")
    list_filter = ("status",)
    search_fields = ("booking__reference", "provider_reference", "transaction_id")
