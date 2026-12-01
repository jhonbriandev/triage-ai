from django.db.models.signals import post_save
from django.dispatch import receiver
from .models import Ticket, Resolution

@receiver(post_save, sender=Resolution)
def assigned_status_after_resolution(sender, instance, created, **kwargs):
    if created:
        instance.ticket.status = Ticket.Status.RESUELTO
        instance.ticket.save(update_fields=["status"])