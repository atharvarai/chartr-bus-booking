from django.db import models


class Route(models.Model):
    # route_id from the source data; kept as the primary key so CSV rows map directly.
    id = models.PositiveIntegerField(primary_key=True)
    code = models.CharField(max_length=64, unique=True)
    agency = models.CharField(max_length=32)
    is_active = models.BooleanField(default=True)

    class Meta:
        ordering = ("code",)

    def __str__(self):
        return self.code


class Stop(models.Model):
    """A stop as it appears on one route. Codes can repeat within a route, so the
    sequence is what identifies a stop on a journey."""

    route = models.ForeignKey(Route, on_delete=models.CASCADE, related_name="stops")
    sequence = models.PositiveIntegerField()
    code = models.CharField(max_length=128)
    name = models.CharField(max_length=255)
    latitude = models.DecimalField(max_digits=10, decimal_places=7)
    longitude = models.DecimalField(max_digits=10, decimal_places=7)

    class Meta:
        ordering = ("route", "sequence")
        constraints = [
            models.UniqueConstraint(fields=("route", "sequence"), name="uniq_stop_route_sequence"),
        ]

    def __str__(self):
        return f"{self.route.code} #{self.sequence} {self.name}"


class Fare(models.Model):
    route = models.ForeignKey(Route, on_delete=models.CASCADE, related_name="fares")
    is_ac = models.BooleanField()
    boarding_sequence = models.PositiveIntegerField()
    destination_sequence = models.PositiveIntegerField()
    amount_paise = models.PositiveIntegerField()

    class Meta:
        constraints = [
            models.UniqueConstraint(
                fields=("route", "is_ac", "boarding_sequence", "destination_sequence"),
                name="uniq_fare_journey",
            ),
            models.CheckConstraint(
                condition=models.Q(boarding_sequence__lt=models.F("destination_sequence")),
                name="fare_forward_only",
            ),
        ]

    def __str__(self):
        return f"{self.route_id} {self.boarding_sequence}->{self.destination_sequence} ac={self.is_ac}"
