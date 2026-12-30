"""The e-mail changes the directory told: each former e-mail leads to the one
the person has now."""

from django.db import connection

from .models import EmailChange


def lock(mode):
    """Lock the whole table of changes until the end of the transaction."""
    with connection.cursor() as cursor:
        cursor.execute(f"LOCK TABLE {EmailChange._meta.db_table} IN {mode} MODE")


def hold():
    """Keep a change from being told until the end of the transaction, so that
    members read at the current e-mail are written before it. Taken before any
    row lock: a change locks this table first."""
    lock("SHARE")


def known():
    """The changes as {previous: (email, at)}, the whole table locked: two
    changes of one chain are told one after the other."""
    lock("EXCLUSIVE")
    return {
        row.previous_email: (row.email, row.at) for row in EmailChange.objects.all()
    }


def current(changes, email):
    """The e-mail a person has now, from one they had."""
    email = (email or "").lower()
    seen = set()
    while email in changes and email not in seen:
        seen.add(email)
        email = changes[email][0]
    return email


def follow(items, changes=None):
    """Members, or removals, read at the e-mail each person has now."""
    if changes is None:
        changes = leading_from(
            {item["email"].lower() for item in items if item.get("email")}
        )
    if not changes:
        return items
    return [
        {**item, "email": current(changes, item["email"])} if item.get("email") else item
        for item in items
    ]


def leading_from(emails):
    """The changes on the way from these e-mails to the ones people have now."""
    changes, step = {}, set(emails)
    while step:
        found = {
            row.previous_email: (row.email, row.at)
            for row in EmailChange.objects.filter(previous_email__in=step)
        }
        changes.update(found)
        step = {email for email, _ in found.values()} - changes.keys()
    return changes


def told(changes, previous, email, at):
    """The changes once `previous` -> `email` at `at` is told, or None when it
    changes nothing: given again, older than the change known for `previous`,
    or older than the changes that brought `email` back to `previous`."""
    if previous == email:
        return None
    if previous in changes and changes[previous][1] >= at:
        return None
    step, seen = email, set()
    while step in changes and step not in seen and changes[step][1] > at:
        seen.add(step)
        step = changes[step][0]
        if step == previous:
            return None
    after = {**changes, previous: (email, at)}
    # The new e-mail is the one the person has now, unless it changed since
    if email in after and after[email][1] < at:
        del after[email]
    return after


def save(before, after):
    """Write the difference between two states of the changes."""
    gone = [previous for previous in before if previous not in after]
    EmailChange.objects.filter(previous_email__in=gone).delete()
    for previous, (email, at) in after.items():
        if before.get(previous) != (email, at):
            EmailChange.objects.update_or_create(
                previous_email=previous, defaults={"email": email, "at": at}
            )
