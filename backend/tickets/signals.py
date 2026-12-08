from django.db.models.signals import post_save
from django.dispatch import receiver
from .models import Ticket, Resolution

@receiver(post_save, sender=Resolution)
def assigned_status_after_resolution(sender, instance, created, **kwargs):
    # Para que el estado se actualice automaticamente a resuelto
    # Debe haberse creado la instancia resolution y ademas esta ingresar un valor
    # is final en true, si pasa el false, no cambiamos el estado
    if  instance.is_final and instance.ticket.status in (Ticket.Status.ABIERTO, Ticket.Status.EN_PROGRESO):
        instance.ticket.status = Ticket.Status.RESUELTO
        instance.ticket.save(update_fields=["status"])