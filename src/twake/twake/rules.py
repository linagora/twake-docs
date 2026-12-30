"""Rules of the platform that Docs does not know, kept by signals."""

import contextlib
import contextvars

from django.db.models import signals
from django.dispatch import receiver

from rest_framework.exceptions import PermissionDenied, ValidationError

from core import models
from core.choices import LinkReachChoices, RoleChoices

_by_the_app = contextvars.ContextVar("twake_by_the_app", default=False)


@contextlib.contextmanager
def by_the_app():
    """The writes of accesses within are the app's own: what the grants give."""
    token = _by_the_app.set(True)
    try:
        yield
    finally:
        _by_the_app.reset(token)


class OwnRoleFromGrant(PermissionDenied):
    """Her rights come from a grant: she does not give herself a direct role."""

    def __init__(self):
        super().__init__({"code": "own_role_from_grant"})


@receiver(signals.pre_save, sender=models.DocumentAccess)
def own_access_saving(sender, instance, **kwargs):
    """Her own access, when her rights come from a grant, follows the grant
    (Crash--, 01/12). Decided on what Docs resolved, whatever the form of the
    request, its parser or its method. The app says which writes are its own;
    any other write for the person of the request is hers."""
    # pylint: disable-next=import-outside-toplevel
    from . import events, views  # noqa: PLC0415

    user = events.current_user()
    if _by_the_app.get() or user is None or instance.user_id != user.pk:
        return
    if views.own_role_from_grant(user, instance.document):
        raise OwnRoleFromGrant()


@receiver(signals.pre_save, sender=models.DocumentAccess)
def direct_role_saving(sender, instance, update_fields, **kwargs):
    """Whether a role is given by hand here: another than before, or the same
    named by the write. A save that only moves the line to another person, or
    that names no role, gives none."""
    before = (
        None
        if _by_the_app.get()
        else models.DocumentAccess.objects.filter(pk=instance.pk).values_list("role", flat=True).first()
    )
    instance.twake_role_given = before is not None and (
        instance.role != before or "role" in (update_fields or ())
    )


@receiver(signals.post_save, sender=models.DocumentAccess)
def direct_role_saved(sender, instance, **kwargs):
    """A role given by hand on an access a grant also gives is held as the
    direct one, whatever the route of Docs: a request for access accepted writes
    the line without its route."""
    # pylint: disable-next=import-outside-toplevel
    from .middleware import hold_direct_role  # noqa: PLC0415

    if instance.twake_role_given:
        hold_direct_role(instance.pk, instance.document_id, instance.role)


@receiver(signals.post_save, sender=models.DocumentAccess)
@receiver(signals.post_delete, sender=models.DocumentAccess)
def creator_access_changed(sender, instance, signal, **kwargs):
    """The proof of a creation goes when its creator is no longer the owner. A
    bulk write sends no signal: the route checks it again."""
    # pylint: disable-next=import-outside-toplevel
    from .models import DocumentGestures  # noqa: PLC0415

    if instance.user_id and (
        signal is signals.post_delete or instance.role != RoleChoices.OWNER
    ):
        DocumentGestures.objects.filter(
            document_id=instance.document_id, document__creator_id=instance.user_id
        ).update(creation_proof=None)


@receiver(signals.pre_save, sender=models.Document)
def link_reach_saving(sender, instance, **kwargs):
    """On the platform a link is private or public, never open to every
    signed-in person of every organization. Checked on the value the link
    route of Docs saves, whatever the form of the request; a document that
    already has this reach is still saved."""
    if (
        instance.link_reach == LinkReachChoices.AUTHENTICATED
        and not instance._state.adding  # noqa: SLF001  # pylint: disable=protected-access
        and models.Document.objects.filter(pk=instance.pk)
        .exclude(link_reach=LinkReachChoices.AUTHENTICATED)
        .exists()
    ):
        raise ValidationError(
            {"link_reach": ["This reach is not available on the platform."]}
        )



@receiver(signals.post_save, sender=models.User)
def user_created(sender, instance, created, **kwargs):
    """A new account gets the accesses of its grants as managed accesses.

    Runs inside `User.save`, before Docs converts the invitations of the person
    into plain accesses: the invitations of grants are dropped first, then the
    grants that still list the person pose their access, managed.
    """
    if not created or not instance.email:
        return
    # pylint: disable-next=import-outside-toplevel
    from .views import recompute_accesses  # noqa: PLC0415

    email = instance.email.lower()
    # One that holds a direct role stays: `give` reads it, or Docs converts it
    models.Invitation.objects.filter(
        email__iexact=email, twake_managed__previous_role=""
    ).delete()
    documents = models.Document.objects.filter(
        twake_grants__members__email=email, twake_grants__members__removed=False
    ).distinct()
    for document in documents:
        recompute_accesses(document, notify=False)
