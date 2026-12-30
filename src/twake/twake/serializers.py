"""Serializers of the twake routes."""

import datetime
import re

from django.conf import settings

from rest_framework import serializers

from core.choices import RoleChoices

from .models import Grant, SourceKind, normalize_instance

LABEL = r"[a-z0-9](?:[a-z0-9-]*[a-z0-9])?"
HOST = re.compile(rf"{LABEL}(?:\.{LABEL})*(?::\d{{1,5}})?", re.IGNORECASE | re.ASCII)
# How far ahead of the clock of Docs a date of the side service may be
CLOCK_SKEW = datetime.timedelta(minutes=5)


class MillisecondDateTimeField(serializers.DateTimeField):
    """RFC 3339 in UTC to the millisecond, the form the side service compares."""

    def to_representation(self, value):
        if value is None:
            return None
        return (
            value.astimezone(datetime.timezone.utc)
            .isoformat(timespec="milliseconds")
            .replace("+00:00", "Z")
        )


class PlacementSerializer(serializers.Serializer):
    """Where Drive wants the pointer of a document created from it."""

    instance = serializers.CharField(max_length=255)
    dir_id = serializers.CharField(max_length=255)

    def validate_instance(self, value):
        # The rule of asHost in the side service, which drops the command of any
        # other instance: the document would have no pointer
        host, colon, port = value.partition(":")
        try:
            ascii_host = host.encode("idna").decode()
        except UnicodeError:
            ascii_host = ""
        if not HOST.fullmatch(ascii_host + colon + port):
            raise serializers.ValidationError("Not a host, with an optional port.")
        # Docs keeps instances in lowercase, and the side service compares them
        return value.lower()


class CreateDocumentSerializer(serializers.Serializer):
    """`POST /api/v1.0/twake/documents/`."""

    title = serializers.CharField(max_length=255, required=False, allow_blank=True)
    placement = PlacementSerializer(required=False)
    # Markdown, as the CREATE intent of another app gives it
    content = serializers.CharField(
        max_length=100_000, required=False, trim_whitespace=False
    )


class GrantSerializer(serializers.ModelSerializer):
    """A group or shared drive sharing of a document."""

    members_as_of = MillisecondDateTimeField(read_only=True)

    class Meta:
        model = Grant
        fields = [
            "id",
            "document",
            "source_kind",
            "source_id",
            "name",
            "member_count",
            "role",
            "organization_id",
            "external_id",
            "owner_instance",
            "members_as_of",
            "created_at",
            "updated_at",
        ]
        read_only_fields = ["id", "document", "created_at", "updated_at"]

    def validate_source_kind(self, value):
        if (
            self.instance is None
            and value != SourceKind.GROUP
            and not self.context.get("admin")
        ):
            raise serializers.ValidationError(
                "Only groups are shared from the modal; shared drives follow the "
                "pointer."
            )
        return value

    def validate_role(self, value):
        if value == RoleChoices.OWNER:
            raise serializers.ValidationError("A group cannot own a document.")
        return value


class GroupGrantSerializer(serializers.Serializer):
    """`POST …/grants/` from the modal: a group, named by its organization and
    its LDAP id. Docs computes the rest."""

    source_kind = serializers.ChoiceField(choices=[SourceKind.GROUP])
    organization_id = serializers.CharField(max_length=255)
    external_id = serializers.CharField(max_length=255)
    name = serializers.CharField(max_length=255, required=False, allow_blank=True)
    role = serializers.ChoiceField(
        choices=[r for r in RoleChoices.values if r != RoleChoices.OWNER]
    )

    def validate_external_id(self, value):
        # A segment of a URL to the directory: "." or ".." would be dropped there
        if value.strip() in (".", ".."):
            raise serializers.ValidationError("Not an id of a group.")
        return value


class GrantChangeSerializer(serializers.ModelSerializer):
    """`PATCH …/grants/{id}/` from the modal: the role and the name only."""

    class Meta:
        model = Grant
        fields = ["role", "name"]

    def validate_role(self, value):
        if value == RoleChoices.OWNER:
            raise serializers.ValidationError("A group cannot own a document.")
        return value


class GrantDisplaySerializer(serializers.ModelSerializer):
    """A grant as a person who reads the document by its link sees it: no id
    of the directory."""

    class Meta:
        model = Grant
        fields = ["id", "source_kind", "name", "role", "member_count"]


class ShareByEmailSerializer(serializers.Serializer):
    """`POST /api/v1.0/twake/documents/{id}/accesses/`: a recipient by email."""

    email = serializers.EmailField()
    role = serializers.ChoiceField(choices=RoleChoices.choices)


class EnsureUserSerializer(serializers.Serializer):
    """`POST /twake/users/`: a user known from the Workplace, before any login."""

    sub = serializers.CharField(max_length=255)
    email = serializers.EmailField()
    full_name = serializers.CharField(max_length=255, required=False, allow_blank=True)
    language = serializers.ChoiceField(
        choices=[lang[0] for lang in settings.LANGUAGES], required=False
    )
    workplace_fqdn = serializers.CharField(
        max_length=255, required=False, allow_blank=True
    )
    organization_id = serializers.CharField(
        max_length=255, required=False, allow_blank=True
    )


class EmailChangeSerializer(serializers.Serializer):
    """`POST /twake/users/email/`: a person's e-mail changed in the directory."""

    previous_email = serializers.EmailField()
    email = serializers.EmailField()
    as_of = serializers.DateTimeField()

    def validate_as_of(self, value):
        # Kept, a date ahead of the clock would make every later change look older
        latest = datetime.datetime.now(datetime.timezone.utc) + CLOCK_SKEW
        if value > latest:
            raise serializers.ValidationError("This date is in the future.")
        return value


class UserSettingsSerializer(serializers.Serializer):
    """`PUT /twake/users/settings/`: the common settings of the Workplace."""

    email = serializers.EmailField()
    updated_at = serializers.DateTimeField(required=False)
    language = serializers.ChoiceField(
        choices=[lang[0] for lang in settings.LANGUAGES],
        required=False,
        allow_null=True,
    )
    timezone = serializers.CharField(max_length=64, required=False, allow_null=True)


class EntryPointsSerializer(serializers.Serializer):
    """`POST /twake/entry-points/`: up to a batch of people, named by `sub` or
    email, or by their instance, a tree or not."""

    people = serializers.ListField(
        child=serializers.CharField(max_length=255), required=False, max_length=200
    )
    instances = serializers.ListField(
        child=serializers.CharField(max_length=255), required=False, max_length=200
    )
    within = serializers.UUIDField(required=False)

    def validate(self, attrs):
        size = len(attrs.get("people", [])) + len(attrs.get("instances", []))
        if not 0 < size <= 200:
            raise serializers.ValidationError("From 1 to 200 people or instances.")
        return attrs


class MemberSerializer(serializers.Serializer):
    """A person of a group or a drive, named by their instance, their email, or both."""

    email = serializers.EmailField(required=False, allow_blank=True)
    sub = serializers.CharField(max_length=255, required=False, allow_blank=True)
    workplace_fqdn = serializers.CharField(
        max_length=255, required=False, allow_blank=True
    )
    read_only = serializers.BooleanField(required=False, default=False)

    def validate(self, attrs):
        if not attrs.get("email") and not normalize_instance(attrs.get("workplace_fqdn")):
            raise serializers.ValidationError("An email or an instance is required.")
        return attrs


class GrantMembersSerializer(serializers.Serializer):
    """`PUT /twake/grants/{id}/members/`: the complete list at a date."""

    as_of = serializers.DateTimeField()
    members = MemberSerializer(many=True)


class SourceMembersSerializer(serializers.Serializer):
    """`POST /twake/grants/members/`: members added or removed at a date, on
    every grant of a source."""

    source_kind = serializers.ChoiceField(choices=SourceKind.choices)
    source_id = serializers.CharField(max_length=255)
    at = serializers.DateTimeField()
    add = MemberSerializer(many=True, required=False)
    remove = MemberSerializer(many=True, required=False)


class SourceMemberListSerializer(serializers.Serializer):
    """`PUT /twake/grants/members/`: the complete list of a source at a date,
    for every grant of that source."""

    source_kind = serializers.ChoiceField(choices=SourceKind.choices)
    source_id = serializers.CharField(max_length=255)
    as_of = serializers.DateTimeField()
    members = MemberSerializer(many=True)
    # The owner of an ended drive of a person, who keeps its documents
    owner = MemberSerializer(required=False)


class RecomputeSerializer(serializers.Serializer):
    """`POST /twake/grants/recompute/`: a batch of the documents with grants,
    after a document id."""

    after = serializers.UUIDField(required=False, allow_null=True)
    limit = serializers.IntegerField(min_value=1, max_value=200, default=200)


class ManagedAccessItemSerializer(serializers.Serializer):
    """One member a grant gives access to."""

    email = serializers.EmailField()
    role = serializers.ChoiceField(
        choices=[r for r in RoleChoices.values if r != RoleChoices.OWNER]
    )


class ManagedAccessesSerializer(serializers.Serializer):
    """`PUT /twake/documents/{id}/managed-accesses/`: the wanted state."""

    accesses = ManagedAccessItemSerializer(many=True)


class GrantAsOfSerializer(serializers.Serializer):
    """What makes the side service pose a drive grant: the date of the event,
    and the proof of the creation or the key of the copy."""

    as_of = serializers.DateTimeField(required=False)
    creation_proof = serializers.CharField(max_length=64, required=False)
    copy_key = serializers.CharField(max_length=255, required=False)


class ArrivedDriveSerializer(serializers.Serializer):
    """The shared drive a pointer moved into."""

    source_id = serializers.CharField(max_length=255)
    owner_instance = serializers.CharField(max_length=255)
    name = serializers.CharField(max_length=255, required=False, allow_blank=True)
    # The members of the drive, as the stack read them with the move
    members = MemberSerializer(many=True, required=False)
    members_as_of = serializers.DateTimeField(required=False)

    def validate(self, attrs):
        if ("members" in attrs) != ("members_as_of" in attrs):
            raise serializers.ValidationError("members and members_as_of go together.")
        return attrs


def check_author_pair(attrs):
    """The author of a gesture is named by the email and the instance together."""
    for given, missing in (
        ("author_email", "author_instance"),
        ("author_instance", "author_email"),
    ):
        if given in attrs and missing not in attrs:
            raise serializers.ValidationError(
                {missing: [f"This field is required with {given}."]}
            )


class ApplyGestureSerializer(serializers.Serializer):
    """`POST /twake/documents/{id}/gestures/apply/`: a gesture done in Drive, by
    its author, else by the owner of the instance it was done on, else by the
    person with this `sub`. A move names the drive it left and the one it
    arrived in."""

    field = serializers.ChoiceField(choices=["trash", "restore", "title", "move"])
    as_of = serializers.DateTimeField()
    sub = serializers.CharField(max_length=255, required=False)
    title = serializers.CharField(max_length=255, required=False)
    left = serializers.CharField(max_length=255, required=False)
    arrived = ArrivedDriveSerializer(required=False)
    author_email = serializers.CharField(max_length=255, required=False)
    author_instance = serializers.CharField(max_length=255, required=False)
    owner_instance = serializers.CharField(max_length=255, required=False)
    owner_email = serializers.CharField(
        max_length=255, required=False, allow_blank=True, allow_null=True
    )

    def validate(self, attrs):
        check_author_pair(attrs)
        named = (
            attrs["field"] == "move"
            or "author_email" in attrs
            or "author_instance" in attrs
            or "owner_instance" in attrs
        )
        needed = [] if named else ["sub"]
        if attrs["field"] == "title":
            needed.append("title")
        missing = {name: ["This field is required."] for name in needed if name not in attrs}
        if missing:
            raise serializers.ValidationError(missing)
        return attrs


class CopyDocumentSerializer(serializers.Serializer):
    """`POST /twake/documents/{id}/copies/`: the copy of a file copied in Drive."""

    key = serializers.CharField(max_length=255)
    sub = serializers.CharField(max_length=255, required=False)
    author_email = serializers.CharField(max_length=255, required=False)
    author_instance = serializers.CharField(max_length=255, required=False)
    owner_instance = serializers.CharField(max_length=255, required=False)
    owner_email = serializers.CharField(
        max_length=255, required=False, allow_blank=True, allow_null=True
    )
    title = serializers.CharField(max_length=255, required=False, allow_blank=True)

    def validate(self, attrs):
        check_author_pair(attrs)
        named = {"author_email", "author_instance", "owner_instance"} & attrs.keys()
        if "sub" not in attrs and not named:
            raise serializers.ValidationError({"sub": ["This field is required."]})
        return attrs
