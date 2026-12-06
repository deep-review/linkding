import logging
import operator

from django.contrib.auth.models import User
from django.db import transaction
from django.db.models import QuerySet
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


def rename_tag(tag: Tag, new_name: str) -> int:
    """
    Renames the tag and marks the bookmarks that have it as modified only
    when the name changes, including capitalization changes.
    Returns the number of bookmarks that have the tag.
    """
    if tag.name == new_name:
        return Bookmark.objects.filter(tags=tag).count()

    with transaction.atomic():
        tag.name = new_name
        tag.save()
        # The bookmarks now show the new tag name
        return Bookmark.objects.filter(tags=tag).update(date_modified=timezone.now())


# Bounds each batch of relationship inserts and bookmark timestamp updates
MERGE_BATCH_SIZE = 500


def merge_tags(target_tag: Tag, tag_ids: list[int]) -> int:
    """
    Moves the bookmarks of the given tags owned by the target tag's owner to
    the target tag, then deletes those source tags. Ignores other owners' tags.
    Marks the bookmarks whose tags changed as modified, and returns their number.
    """
    source_tags = list(
        Tag.objects.filter(owner_id=target_tag.owner_id, id__in=tag_ids).exclude(
            id=target_tag.id
        )
    )
    if not source_tags:
        return 0

    BookmarkTag = Bookmark.tags.through

    with transaction.atomic():
        # Get all bookmarks that have any of the source tags. Their tags
        # change also when they already have the target tag, as they lose
        # the source tags.
        affected_bookmarks = Bookmark.objects.filter(tags__in=source_tags)
        count = 0
        last_id = 0
        while bookmark_ids := list(
            affected_bookmarks.filter(id__gt=last_id)
            .order_by("id")
            .values_list("id", flat=True)
            .distinct()[:MERGE_BATCH_SIZE]
        ):
            missing_target_ids = (
                Bookmark.objects.filter(id__in=bookmark_ids)
                .exclude(tags=target_tag)
                .values_list("id", flat=True)
            )
            BookmarkTag.objects.bulk_create(
                [
                    BookmarkTag(tag_id=target_tag.id, bookmark_id=bookmark_id)
                    for bookmark_id in missing_target_ids
                ],
                batch_size=MERGE_BATCH_SIZE,
            )
            _mark_as_modified(target_tag.owner, bookmark_ids)
            count += len(bookmark_ids)
            last_id = bookmark_ids[-1]

        # Remove the source tags together with their relationships
        source_tag_ids = [tag.id for tag in source_tags]
        BookmarkTag.objects.filter(tag_id__in=source_tag_ids).delete()
        Tag.objects.filter(id__in=source_tag_ids).delete()

    return count


def delete_tags(
    user: User, tag_ids: list[int] | None = None, unused_only: bool = False
) -> int:
    """
    Deletes tags of the user. Without tag_ids, all tags of the user are
    considered. With unused_only, only tags that no bookmark uses are deleted.
    Marks the bookmarks that had one of the deleted tags as modified.
    Returns the number of deleted tags.
    """
    tags = _tags_of(user, tag_ids)
    if unused_only:
        tags = tags.filter(bookmark__isnull=True)

    with transaction.atomic():
        if not unused_only:
            # Update while the relationships still identify the affected bookmarks.
            # Keep their IDs in a subquery so bookmark count does not add parameters.
            affected_bookmarks = Bookmark.objects.filter(owner=user, tags__in=tags)
            Bookmark.objects.filter(pk__in=affected_bookmarks.values("pk")).update(
                date_modified=timezone.now()
            )
        _, deleted_per_model = tags.delete()

    return deleted_per_model.get("bookmarks.Tag", 0)


def _tags_of(user: User, tag_ids: list[int] | None) -> QuerySet[Tag]:
    tags = Tag.objects.filter(owner=user)
    if tag_ids is not None:
        tags = tags.filter(id__in=tag_ids)
    return tags


def _mark_as_modified(user: User, bookmark_ids: list[int]) -> int:
    # Tag changes do not save the bookmarks themselves, so update the
    # modification date for clients that sync with modified_since
    if not bookmark_ids:
        return 0
    return Bookmark.objects.filter(owner=user, id__in=bookmark_ids).update(
        date_modified=timezone.now()
    )
