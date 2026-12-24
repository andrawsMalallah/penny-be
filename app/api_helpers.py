"""Small building blocks shared by the finance and identity API modules."""

import unicodedata
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from django.db.models import QuerySet
from rest_framework import serializers
from rest_framework.pagination import PageNumberPagination
from rest_framework.request import Request
from rest_framework.response import Response

# Characters that look like nothing although Unicode does not class them as invisible.
BLANK_CHARACTERS = {
    "\u034f",
    "\u115f",
    "\u1160",
    "\u2800",
    "\u3164",
    "\uffa0",
    *map(chr, range(0xFE00, 0xFE10)),
}
# These join or color emoji, so they are kept there and nowhere else.
EMOJI_JOINERS = {"\u200d", "\ufe0f"}


def is_invisible(character: str) -> bool:
    return character in BLANK_CHARACTERS or unicodedata.category(character) == "Cf"


def validated_input(serializer_class: type[serializers.Serializer], data: object) -> dict:
    """Return the cleaned values, or raise the 400 response for invalid input."""
    serializer = serializer_class(data=data)
    serializer.is_valid(raise_exception=True)
    return serializer.validated_data


def paginated(
    records: QuerySet | list, serializer_class: type[serializers.Serializer], request: Request
) -> Response:
    paginator = PageNumberPagination()
    page = paginator.paginate_queryset(records, request)
    rows = serializer_class(page, many=True, context={"request": request}).data
    return paginator.get_paginated_response(rows)


class TimezoneField(serializers.CharField):
    """An IANA timezone name such as Asia/Baghdad."""

    def __init__(self, **kwargs: object) -> None:
        super().__init__(max_length=100, **kwargs)

    def run_validators(self, value: str) -> None:
        super().run_validators(value)
        try:
            ZoneInfo(value)
        except (ZoneInfoNotFoundError, ValueError) as error:
            raise serializers.ValidationError("Choose a valid device timezone.") from error


class RecordNameField(serializers.CharField):
    """The user's name for a record, without invisible letters that could hide a duplicate."""

    def __init__(self, **kwargs: object) -> None:
        super().__init__(max_length=100, **kwargs)

    def to_internal_value(self, data: object) -> str:
        visible = ""
        for character in unicodedata.normalize("NFC", super().to_internal_value(data)):
            follows_emoji = visible and (
                visible[-1] in EMOJI_JOINERS or unicodedata.category(visible[-1]) in {"So", "Sk"}
            )
            if not is_invisible(character) or (character in EMOJI_JOINERS and follows_emoji):
                visible += character
        name = " ".join(visible.rstrip("\u200d").split())
        if not name and not self.allow_blank:
            self.fail("blank")
        return name


class SearchField(serializers.CharField):
    """Optional list search text; a blank value means no filter."""

    def __init__(self, **kwargs: object) -> None:
        super().__init__(max_length=100, required=False, allow_blank=True, **kwargs)
