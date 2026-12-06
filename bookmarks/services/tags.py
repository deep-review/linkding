import logging
import operator

from django.contrib.auth.models import User
from django.db import transaction
from django.utils import timezone

from bookmarks.models import Bookmark, Tag
from bookmarks.utils import unique

logger = logging.getLogger(__name__)


def get_or_create_tags(tag_names: list[str], user: User):
    tags = [get_or_create_tag(tag_name, user) for tag_name in tag_names]
    return unique(tags, operator.attrgetter("id"))


def get_or_create_tag(name: str, user: User):
    try:
        return Tag.objects.get(name__iexact=name, owner=user)
    except Tag.DoesNotExist:
        tag = Tag(name=name, owner=user)
        tag.date_added = timezone.now()
        tag.save()
        return tag
    except Tag.MultipleObjectsReturned:
        # Legacy databases might contain duplicate tags with different capitalization
        first_tag = Tag.objects.filter(name__iexact=name, owner=user).first()
        message = (
            f"Found multiple tags for the name '{name}' with different capitalization. "
            f"Using the first tag with the name '{first_tag.name}'. "
            "Since v.1.2 tags work case-insensitive, which means duplicates of the same name are not allowed anymore. "
            "To solve this error remove the duplicate tag in admin."
        )
        logger.error(message)
        return first_tag


def get_tagged_bookmarks(tag_name: str):
    return Bookmark.objects.filter(tags__name__iexact=tag_name)


def rename_tag(tag: Tag, new_name: str) -> Tag:
    tag.name = new_name
    tag.save()
    return tag


def merge_tags(target_tag: Tag, tag_ids: list[int]) -> int:
    """
    Moves the bookmarks of the given tags to the target tag, then deletes the
    given tags. Returns the number of bookmarks that received the target tag.
    """
    source_tags = list(Tag.objects.filter(id__in=tag_ids).exclude(id=target_tag.id))
    if not source_tags:
        return 0

    BookmarkTag = Bookmark.tags.through

    with transaction.atomic():
        # Get all bookmarks that have any of the source tags, but do not
        # already have the target tag
        bookmark_ids = list(
            Bookmark.objects.filter(tags__in=source_tags)
            .exclude(tags=target_tag)
            .values_list("id", flat=True)
            .distinct()
        )

        BookmarkTag.objects.bulk_create(
            [
                BookmarkTag(tag_id=target_tag.id, bookmark_id=bookmark_id)
                for bookmark_id in bookmark_ids
            ]
        )

        # Remove the source tags together with their relationships
        source_tag_ids = [tag.id for tag in source_tags]
        BookmarkTag.objects.filter(tag_id__in=source_tag_ids).delete()
        Tag.objects.filter(id__in=source_tag_ids).delete()

    return len(bookmark_ids)


def delete_tags(
    user: User, tag_ids: list[int] | None = None, unused_only: bool = False
) -> int:
    """
    Deletes tags of the user. Without tag_ids, all tags of the user are
    considered. With unused_only, only tags that no bookmark uses are deleted.
    Deleting a tag also removes it from the bookmarks that have it; the
    bookmarks themselves are kept. Returns the number of deleted tags.
    """
    tags = Tag.objects.filter(owner=user, id__in=tag_ids)
    if unused_only:
        tags = tags.filter(bookmark__isnull=True)

    _, deleted_per_model = tags.delete()
    return deleted_per_model.get("bookmarks.Tag", 0)
